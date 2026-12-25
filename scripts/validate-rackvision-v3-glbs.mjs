#!/usr/bin/env node
/**
 * RackVision v3.1 GLB contract checker (docs/plans/rackvision_3d_blender_asset_and_slot_spec.md §2-§4, §11.2).
 * Dependency-free: parses GLB containers directly.
 *
 *   node scripts/validate-rackvision-v3-glbs.mjs [--assets <glob,list>...] [--report-legacy] [--json]
 *        [--public-dir D] [--build-dir D] [--catalog-dir D] [--decoders-dir D]
 *        [--allow-missing-lods] [--allow-missing-images] [--no-parity] [--no-registry-check] [--max-library-mb N]
 *
 *   (no args)         whole library: every top-level / lod1 / lod2 GLB must be v3.1 (final Phase 5 gate)
 *   --assets a,b,fru_*  only those assets (+ their lod1/lod2 variants); names may omit ".glb"; globs allowed
 *   --report-legacy   GLBs without scenes[0].extras.nexoraAssetSpec are reported as LEGACY (never fail the run);
 *                     v3.1 GLBs are still fully enforced. Library size budget is still enforced.
 *
 * Checks per GLB: container, NaN/Inf (all float vertex attributes + node transforms), bbox == extras.dimensionsM (+-1mm),
 * mountReference origin rules, floorOffsetY, unique node names (+ Blender ".001" suffix ban), single NEXORA_ASSET_ROOT,
 * required scene extras, anchor / LED / drawer node extras, TEXCOORD_0, embedded textures only (no external uri),
 * offline: Draco/Meshopt/KTX2 only when public/decoders has local WASM, per-category triangle / material / texture / size
 * budgets (+ LOD tier budgets), registry cross-check, lod1/lod2 + thumbnails presence.
 * Library checks: total public/assets/3d size (excl. campus-trees) <= 80 MB; assets/build/glb == public/assets/3d bytes.
 * Exit code 1 when any error is found.
 */
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

// ------------------------------------------------------------------ args
const argv = process.argv.slice(2);
const flags = new Set();
const opts = {
  assets: [],
  publicDir: path.join(ROOT, 'public/assets/3d'),
  buildDir: path.join(ROOT, 'assets/build/glb'),
  catalogDir: path.join(ROOT, 'assets/catalog'),
  decodersDir: path.join(ROOT, 'public/decoders'),
  maxLibraryMb: 80,
};
const FLAGS = ['report-legacy', 'json', 'allow-missing-lods', 'allow-missing-images', 'no-parity', 'no-registry-check', 'help'];
for (let i = 0; i < argv.length; i++) {
  const a = argv[i];
  if (a === '--assets') { while (argv[i + 1] && !argv[i + 1].startsWith('--')) opts.assets.push(...argv[++i].split(',').filter(Boolean)); }
  else if (a === '--public-dir') opts.publicDir = path.resolve(argv[++i]);
  else if (a === '--build-dir') opts.buildDir = path.resolve(argv[++i]);
  else if (a === '--catalog-dir') opts.catalogDir = path.resolve(argv[++i]);
  else if (a === '--decoders-dir') opts.decodersDir = path.resolve(argv[++i]);
  else if (a === '--max-library-mb') opts.maxLibraryMb = Number(argv[++i]);
  else if (a.startsWith('--') && FLAGS.includes(a.slice(2))) flags.add(a.slice(2));
  else { console.error(`Unknown argument: ${a}`); process.exit(2); }
}
if (flags.has('help')) { console.log(fs.readFileSync(fileURLToPath(import.meta.url), 'utf8').split('*/')[0]); process.exit(0); }

// ------------------------------------------------------------------ constants (spec)
const U = 0.04445;
const TOL = 0.001; // +-1 mm
const MOUNT_REFS = ['rack_u1_floor', 'center_full_depth', 'front_rail', 'rear_rail', 'floor', 'wall', 'anchor_origin'];
const WIDTH_CLASSES = ['full_19in', 'half_width', 'rack_600', 'rack_800', 'open_frame', 'module', 'facility'];
const AIRFLOWS = ['front_to_back', 'back_to_front', 'side_to_side', 'downflow', 'upflow', 'none'];
const LOD_TIERS = ['LOD0', 'LOD1', 'LOD2'];
const DIM_STATUS = ['verified_official', 'verified_manual', 'generic_standard', 'estimated', 'pending_verification', 'confirmed'];
const SLOT_KINDS = ['lpu', 'mpu', 'sfu', 'subslot', 'nim_ehwic', 'pic', 'psu', 'fan', 'drive_bay', 'pcie', 'ocp_nic', 'blade', 'ctrl', 'nic_bay', 'cassette', 'ups_power_mod', 'ups_bypass', 'ups_ctrl', 'battery_shelf', 'battery_cell', 'odf_tray', 'door_front', 'door_rear_l', 'door_rear_r', 'roof_fan', 'pdu_0u', 'cable_duct', 'mccb_bay', 'hmi_bay', 'blank'];
const MEDIA = ['rj45', 'sfp', 'sfp_plus', 'sfp28', 'qsfp_plus', 'qsfp28', 'qsfp56', 'qsfpdd', 'qsfp112', 'osfp', 'lc_duplex', 'sc_simplex', 'sc_duplex', 'mpo12', 'mpo16', 'stack_dedicated', 'console_rj45', 'mgmt_rj45', 'usb'];
const FORBIDDEN_COMPRESSION = ['KHR_draco_mesh_compression', 'EXT_meshopt_compression', 'KHR_meshopt_compression', 'KHR_texture_basisu'];
const ALLOWED_EXTENSIONS = ['KHR_materials_emissive_strength', 'EXT_texture_webp'];
const REQUIRED_SCENE_EXTRAS = ['nexoraAssetSpec', 'assetKey', 'assetVersion', 'vendor', 'family', 'category', 'lodTier', 'heightU', 'widthClass', 'dimensionsM', 'mountReference', 'railFaceZ', 'floorOffsetY', 'airflowDirection', 'dimensionStatus'];
const MIN_SCENE_EXTRAS_LOD = ['nexoraAssetSpec', 'assetKey', 'vendor', 'lodTier', 'heightU', 'dimensionsM', 'mountReference', 'floorOffsetY'];
const MIN_Y_LUMA = 33.2, MAX_Y_LUMA = 225.2; // luma of #1B222C / #DCE2E8

// §4.4 budgets: [maxTris, maxTex px, maxStaticMaterials, targetSizeKB]
const BUDGETS = {
  rack: [24000, 1024, 6, 800],
  box: [15000, 1024, 5, 500],
  chassis: [20000, 2048, 6, 900],
  fru: [6500, 512, 4, 280],
  server: [14000, 1024, 5, 600],
  caddy: [2000, 512, 3, 120],
  facility: [26000, 2048, 7, 1100],
  connector: [2500, 512, 3, 150],
  building: [22000, 1024, 6, 900],
};
const LOD_TRIS = { LOD1: { big: 3000, device: 1200 }, LOD2: { big: 300, device: 300 } };

// ------------------------------------------------------------------ issue collection
const results = [];
const globalIssues = [];
function newResult(rel) { const r = { file: rel, status: 'OK', legacy: false, errors: [], warnings: [], info: {} }; results.push(r); return r; }
const err = (r, m) => r.errors.push(m);
const wrn = (r, m) => r.warnings.push(m);

// ------------------------------------------------------------------ GLB parsing
function parseGlb(buf) {
  if (buf.length < 20) throw new Error('file too small');
  if (buf.readUInt32LE(0) !== 0x46546c67) throw new Error('bad magic (not a GLB)');
  if (buf.readUInt32LE(4) !== 2) throw new Error(`unsupported GLB version ${buf.readUInt32LE(4)}`);
  const total = buf.readUInt32LE(8);
  if (total !== buf.length) throw new Error(`GLB header length ${total} != file size ${buf.length}`);
  let off = 12; let json = null; let bin = null;
  while (off + 8 <= buf.length) {
    const len = buf.readUInt32LE(off); const type = buf.readUInt32LE(off + 4);
    const start = off + 8; const end = start + len;
    if (end > buf.length) throw new Error('chunk overruns file');
    if (type === 0x4e4f534a && !json) json = JSON.parse(buf.subarray(start, end).toString('utf8'));
    else if (type === 0x004e4942 && !bin) bin = buf.subarray(start, end);
    off = end;
  }
  if (!json) throw new Error('missing JSON chunk');
  return { json, bin };
}
const COMP = { 5120: [Int8Array, 1], 5121: [Uint8Array, 1], 5122: [Int16Array, 2], 5123: [Uint16Array, 2], 5125: [Uint32Array, 4], 5126: [Float32Array, 4] };
const NCOMP = { SCALAR: 1, VEC2: 2, VEC3: 3, VEC4: 4, MAT2: 4, MAT3: 9, MAT4: 16 };
function readAccessor(json, bin, idx) {
  const acc = json.accessors?.[idx];
  if (!acc) throw new Error(`accessor ${idx} missing`);
  if (acc.sparse) throw new Error(`accessor ${idx} uses sparse storage (unsupported by validator)`);
  const [Ctor, size] = COMP[acc.componentType] ?? [];
  if (!Ctor) throw new Error(`accessor ${idx} bad componentType ${acc.componentType}`);
  const n = NCOMP[acc.type]; const count = acc.count;
  if (acc.bufferView === undefined) return { acc, data: new Float64Array(count * n), n, count }; // zero-filled per spec
  const bv = json.bufferViews[acc.bufferView];
  if (!bin) throw new Error('BIN chunk missing');
  const stride = bv.byteStride || n * size;
  const base = (bv.byteOffset || 0) + (acc.byteOffset || 0);
  if (base + stride * (count - 1) + n * size > bin.length) throw new Error(`accessor ${idx} reads past BIN chunk`);
  const out = new Float64Array(count * n);
  const dv = new DataView(bin.buffer, bin.byteOffset, bin.byteLength);
  const get = { 5120: 'getInt8', 5121: 'getUint8', 5122: 'getInt16', 5123: 'getUint16', 5125: 'getUint32', 5126: 'getFloat32' }[acc.componentType];
  for (let i = 0; i < count; i++) for (let c = 0; c < n; c++) {
    const o = base + i * stride + c * size;
    let v = size === 1 ? dv[get](o) : dv[get](o, true);
    if (acc.normalized && acc.componentType !== 5126) v = Math.max(v / ({ 5120: 127, 5121: 255, 5122: 32767, 5123: 65535 }[acc.componentType] ?? 1), -1);
    out[i * n + c] = v;
  }
  return { acc, data: out, n, count };
}

// ------------------------------------------------------------------ matrices (column-major 4x4)
const I4 = () => [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1];
function mul(a, b) { const o = new Array(16).fill(0); for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++) for (let k = 0; k < 4; k++) o[c * 4 + r] += a[k * 4 + r] * b[c * 4 + k]; return o; }
function trs(t = [0, 0, 0], q = [0, 0, 0, 1], s = [1, 1, 1]) {
  const [x, y, z, w] = q; const x2 = x + x, y2 = y + y, z2 = z + z;
  const xx = x * x2, xy = x * y2, xz = x * z2, yy = y * y2, yz = y * z2, zz = z * z2, wx = w * x2, wy = w * y2, wz = w * z2;
  return [(1 - (yy + zz)) * s[0], (xy + wz) * s[0], (xz - wy) * s[0], 0, (xy - wz) * s[1], (1 - (xx + zz)) * s[1], (yz + wx) * s[1], 0, (xz + wy) * s[2], (yz - wx) * s[2], (1 - (xx + yy)) * s[2], 0, t[0], t[1], t[2], 1];
}
const localMatrix = (n) => (n.matrix ? n.matrix.slice() : trs(n.translation, n.rotation, n.scale));
const xform = (m, x, y, z) => [m[0] * x + m[4] * y + m[8] * z + m[12], m[1] * x + m[5] * y + m[9] * z + m[13], m[2] * x + m[6] * y + m[10] * z + m[14]];

// ------------------------------------------------------------------ image header parsing
function imageInfo(buf) {
  if (buf.length >= 24 && buf.readUInt32BE(0) === 0x89504e47) return { mime: 'image/png', w: buf.readUInt32BE(16), h: buf.readUInt32BE(20) };
  if (buf.length > 4 && buf[0] === 0xff && buf[1] === 0xd8) {
    let o = 2;
    while (o + 9 < buf.length) {
      if (buf[o] !== 0xff) { o++; continue; }
      const m = buf[o + 1]; const len = buf.readUInt16BE(o + 2);
      if (m >= 0xc0 && m <= 0xcf && ![0xc4, 0xc8, 0xcc].includes(m)) return { mime: 'image/jpeg', h: buf.readUInt16BE(o + 5), w: buf.readUInt16BE(o + 7) };
      o += 2 + len;
    }
    return { mime: 'image/jpeg', w: 0, h: 0 };
  }
  if (buf.length >= 30 && buf.toString('latin1', 0, 4) === 'RIFF' && buf.toString('latin1', 8, 12) === 'WEBP') {
    const fmt = buf.toString('latin1', 12, 16);
    if (fmt === 'VP8 ') return { mime: 'image/webp', w: buf.readUInt16LE(26) & 0x3fff, h: buf.readUInt16LE(28) & 0x3fff };
    if (fmt === 'VP8L') { const b = buf.readUInt32LE(21); return { mime: 'image/webp', w: (b & 0x3fff) + 1, h: ((b >> 14) & 0x3fff) + 1 }; }
    if (fmt === 'VP8X') return { mime: 'image/webp', w: (buf[24] | (buf[25] << 8) | (buf[26] << 16)) + 1, h: (buf[27] | (buf[28] << 8) | (buf[29] << 16)) + 1 };
  }
  return null;
}

// ------------------------------------------------------------------ catalogs (cross-checks)
function loadJson(p) { try { return JSON.parse(fs.readFileSync(p, 'utf8')); } catch { return null; } }
const registry = flags.has('no-registry-check') ? null : loadJson(path.join(opts.catalogDir, 'asset_registry.json'));
const fruCatalog = flags.has('no-registry-check') ? null : loadJson(path.join(opts.catalogDir, 'fru_catalog.json'));
const regByKey = new Map((registry ?? []).map((e) => [e.asset_key, e]));
const fruByKey = new Map((fruCatalog?.frus ?? []).map((e) => [e.fru_key, e]));

// ------------------------------------------------------------------ helpers
const isNum = (v) => typeof v === 'number' && Number.isFinite(v);
const isVec = (v, n) => Array.isArray(v) && v.length === n && v.every(isNum);
const near = (a, b, tol = TOL) => Math.abs(a - b) <= tol;
const fmt = (v) => (Array.isArray(v) ? `[${v.map((x) => +x.toFixed(5)).join(', ')}]` : String(+Number(v).toFixed(5)));
const dirOfLod = (rel) => (rel.startsWith('lod1/') ? 'LOD1' : rel.startsWith('lod2/') ? 'LOD2' : 'LOD0');
function classify(key, ex) {
  const cat = String(ex?.category ?? '').toLowerCase();
  const mr = ex?.mountReference;
  if (key.startsWith('fru_') || cat.startsWith('fru')) return /drive_caddy|odf_tray|caddy|tray/.test(cat + key) && !/psu|fan|supervisor/.test(cat) ? 'caddy' : 'fru';
  if (mr === 'rack_u1_floor' || /^rack_/.test(key) || cat === 'rack') return 'rack';
  if (/^(optic|plug|mep|cable)_/.test(key) || /connector|optic|plug|mep|prop/.test(cat)) return 'connector';
  if (/^building_/.test(key) || /building/.test(cat)) return 'building';
  if (mr === 'floor' || mr === 'wall' || /^room_/.test(key) || /facility|ups|crac|pdf|pdu_cab|odf_cab|battery/.test(cat)) return 'facility';
  if (/chassis/.test(cat) || /chassis/.test(key)) return 'chassis';
  if (/server|storage|compute|blade/.test(cat)) return 'server';
  return 'box';
}

// ------------------------------------------------------------------ per-file validation
function validateGlb(file, rel, r) {
  const buf = fs.readFileSync(file);
  let glb;
  try { glb = parseGlb(buf); } catch (e) { err(r, `container: ${e.message}`); return null; }
  const { json, bin } = glb;
  const key = path.basename(file, '.glb');
  const lodDir = dirOfLod(rel);
  const sceneIdx = json.scene ?? 0;
  const scene = json.scenes?.[sceneIdx];
  const extras = scene?.extras ?? null;
  const isV3 = extras?.nexoraAssetSpec === '3.1';
  const legacy = !isV3;
  const sink = legacy && flags.has('report-legacy') ? { err: (m) => r.warnings.push(`legacy: ${m}`), wrn: () => {} } : { err: (m) => err(r, m), wrn: (m) => wrn(r, m) };
  const E = sink.err; const W = sink.wrn;
  r.legacy = legacy; r.info.sizeBytes = buf.length;
  if (legacy) {
    if (flags.has('report-legacy')) r.warnings.push('legacy: not a v3.1 asset (scenes[0].extras.nexoraAssetSpec missing)');
    else err(r, `not v3.1: scenes[0].extras.nexoraAssetSpec !== "3.1" (found ${JSON.stringify(extras?.nexoraAssetSpec)})`);
  }

  // --- extensions / offline
  const used = json.extensionsUsed ?? []; const required = json.extensionsRequired ?? [];
  for (const ext of used) {
    if (FORBIDDEN_COMPRESSION.includes(ext)) {
      const decoderOk = fs.existsSync(opts.decodersDir) && walk(opts.decodersDir).some((f) => /\.wasm$/i.test(f));
      if (!decoderOk) E(`offline: uses ${ext} but no local decoder WASM found in ${path.relative(ROOT, opts.decodersDir) || opts.decodersDir} (Draco/Meshopt/KTX2 would fetch from CDN)`);
      else W(`uses ${ext}; local decoder present - verify GLTFLoader/useGLTF.setDecoderPath points at public/decoders and re-test offline`);
    } else if (!ALLOWED_EXTENSIONS.includes(ext)) {
      (required.includes(ext) ? E : W)(`non-core extension ${ext}${required.includes(ext) ? ' (required)' : ''}; spec §4.2 allows only glTF 2.0 core + KHR_materials_emissive_strength (GLTFExporter round-trip risk)`);
    }
  }
  for (const ext of required) if (!used.includes(ext)) W(`extensionsRequired lists ${ext} but extensionsUsed does not`);
  r.info.extensions = used;

  // --- nodes: names, root, transforms
  const nodes = json.nodes ?? [];
  const names = new Map();
  nodes.forEach((n, i) => {
    if (!n.name) { W(`node #${i} has no name`); return; }
    if (names.has(n.name)) E(`duplicate node name "${n.name}" (nodes #${names.get(n.name)} and #${i})`); else names.set(n.name, i);
    if (/\.\d{3}$/.test(n.name)) E(`node "${n.name}" has a Blender duplicate suffix (.001) - rename to a unique spec name`);
    for (const k of ['matrix', 'translation', 'rotation', 'scale']) if (n[k] && !n[k].every(Number.isFinite)) E(`node "${n.name ?? i}" has non-finite ${k}`);
  });
  const roots = scene?.nodes ?? [];
  if (!scene) E('no scene');
  if (roots.length !== 1) E(`scene must have exactly one top-level node (NEXORA_ASSET_ROOT), found ${roots.length}`);
  else {
    const rn = nodes[roots[0]];
    if (rn.name !== 'NEXORA_ASSET_ROOT') E(`top-level node is "${rn.name}", expected NEXORA_ASSET_ROOT`);
    if (rn.mesh !== undefined || rn.camera !== undefined) E('NEXORA_ASSET_ROOT must be an Empty (no mesh/camera)');
    const lm = localMatrix(rn);
    if (!lm.every((v, i) => near(v, I4()[i], 1e-6))) E('NEXORA_ASSET_ROOT must have identity transform (apply rotation/scale before export)');
  }
  if ([...names.keys()].filter((n) => n === 'NEXORA_ASSET_ROOT').length > 1) E('multiple NEXORA_ASSET_ROOT nodes');

  // --- traverse: world bbox, tris, materials per node
  const bbox = { min: [Infinity, Infinity, Infinity], max: [-Infinity, -Infinity, -Infinity] };
  let tris = 0; let verts = 0;
  const finiteChecked = new Set(); const matUse = new Map(); // material idx -> Set(nodeName)
  const meshNodes = []; const seen = new Set();
  const noUvMeshes = [];
  function visit(idx, parent, depth) {
    if (seen.has(idx) || depth > 64) { if (seen.has(idx)) E(`node graph cycle/shared child at #${idx}`); return; }
    seen.add(idx);
    const n = nodes[idx]; const m = mul(parent, localMatrix(n));
    if (n.mesh !== undefined) {
      const mesh = json.meshes?.[n.mesh];
      if (!mesh) { E(`node "${n.name}" references missing mesh ${n.mesh}`); }
      else for (const [pi, prim] of mesh.primitives.entries()) {
        const mode = prim.mode ?? 4;
        const posIdx = prim.attributes?.POSITION;
        if (posIdx === undefined) { E(`node "${n.name}" primitive ${pi} has no POSITION`); continue; }
        let pos;
        try { pos = readAccessor(json, bin, posIdx); } catch (e) { E(`node "${n.name}": ${e.message}`); continue; }
        if (pos.acc.componentType !== 5126) W(`node "${n.name}" POSITION is not FLOAT (quantized meshes need KHR_mesh_quantization, not in spec)`);
        for (const [an, ai] of Object.entries(prim.attributes)) {
          if (finiteChecked.has(ai)) continue; finiteChecked.add(ai);
          try { const a = readAccessor(json, bin, ai); if (a.acc.componentType === 5126) for (let i = 0; i < a.data.length; i++) if (!Number.isFinite(a.data[i])) { E(`NaN/Inf in ${an} of "${n.name}" (accessor ${ai}, element ${Math.floor(i / a.n)})`); break; } } catch (e) { E(`${an} of "${n.name}": ${e.message}`); }
        }
        let triCount = 0;
        if (prim.indices !== undefined) {
          try {
            const ia = readAccessor(json, bin, prim.indices);
            let mx = -1; for (let i = 0; i < ia.data.length; i++) if (ia.data[i] > mx) mx = ia.data[i];
            if (mx >= pos.count) E(`node "${n.name}" index ${mx} >= vertex count ${pos.count}`);
            triCount = mode === 4 ? ia.count / 3 : mode === 5 || mode === 6 ? Math.max(0, ia.count - 2) : 0;
            if (mode === 4 && ia.count % 3) E(`node "${n.name}" index count ${ia.count} not divisible by 3`);
          } catch (e) { E(`indices of "${n.name}": ${e.message}`); }
        } else triCount = mode === 4 ? pos.count / 3 : 0;
        tris += triCount; verts += pos.count;
        for (let i = 0; i < pos.count; i++) {
          const w = xform(m, pos.data[i * 3], pos.data[i * 3 + 1], pos.data[i * 3 + 2]);
          for (let a = 0; a < 3; a++) { if (w[a] < bbox.min[a]) bbox.min[a] = w[a]; if (w[a] > bbox.max[a]) bbox.max[a] = w[a]; }
        }
        const mi = prim.material ?? -1;
        if (!matUse.has(mi)) matUse.set(mi, new Set()); matUse.get(mi).add(n.name ?? `#${idx}`);
        meshNodes.push({ name: n.name ?? `#${idx}`, triCount, mi, hasUv: prim.attributes.TEXCOORD_0 !== undefined, uvIdx: prim.attributes.TEXCOORD_0, mode, nodeExtras: n.extras });
      }
    }
    for (const c of n.children ?? []) visit(c, m, depth + 1);
  }
  for (const rIdx of roots) visit(rIdx, I4(), 0);
  const hasGeom = isFinite(bbox.min[0]);
  const dims = hasGeom ? bbox.max.map((v, i) => v - bbox.min[i]) : null;
  const center = hasGeom ? bbox.max.map((v, i) => (v + bbox.min[i]) / 2) : null;
  r.info.tris = tris; r.info.vertices = verts; r.info.nodes = nodes.length;
  if (hasGeom) { r.info.bboxMin = bbox.min.map((v) => +v.toFixed(5)); r.info.bboxMax = bbox.max.map((v) => +v.toFixed(5)); }
  if (!hasGeom) E('no mesh geometry reachable from the scene root');
  if (tris === 0 && hasGeom) E('zero triangles');

  // --- materials / textures
  const materials = json.materials ?? []; const textures = json.textures ?? []; const images = json.images ?? [];
  const imgReports = [];
  images.forEach((im, i) => {
    if (im.uri !== undefined) { if (String(im.uri).startsWith('data:')) W(`image #${i} is a data: URI (use bufferView-embedded images in GLB)`); else E(`image #${i} references external uri "${im.uri}" (textures must be embedded)`); }
    if (im.bufferView !== undefined && bin) {
      const bv = json.bufferViews[im.bufferView]; const ib = bin.subarray(bv.byteOffset || 0, (bv.byteOffset || 0) + bv.byteLength);
      const info = imageInfo(ib);
      if (!info) { E(`image #${i} is not a decodable PNG/JPEG/WebP header`); return; }
      if (im.mimeType && im.mimeType !== info.mime) W(`image #${i} mimeType ${im.mimeType} != actual ${info.mime}`);
      if (info.mime === 'image/webp' && !used.includes('EXT_texture_webp')) E(`image #${i} is WebP but EXT_texture_webp is not declared in extensionsUsed`);
      imgReports.push({ i, ...info, bytes: ib.length });
    }
  });
  r.info.images = imgReports.map((x) => `${x.w}x${x.h}`);
  const staticMats = new Set(); const ledMats = new Set();
  for (const [mi, users] of matUse) {
    if (mi < 0) continue;
    const allLed = [...users].every((u) => /^(PORT|STATUS)_LED_/.test(u) || /^LED_/.test(u));
    (allLed ? ledMats : staticMats).add(mi);
  }
  r.info.staticMaterials = staticMats.size; r.info.ledMaterials = ledMats.size;
  const matHasTex = (mat) => !!(mat?.pbrMetallicRoughness?.baseColorTexture || mat?.pbrMetallicRoughness?.metallicRoughnessTexture || mat?.normalTexture || mat?.occlusionTexture || mat?.emissiveTexture);
  for (const mi of staticMats) {
    const mat = materials[mi]; if (!mat) continue; const pbr = mat.pbrMetallicRoughness ?? {};
    const emissive = (mat.emissiveFactor ?? [0, 0, 0]).some((v) => v > 0) || !!mat.emissiveTexture;
    const transparent = mat.alphaMode && mat.alphaMode !== 'OPAQUE';
    if (!pbr.baseColorTexture && !emissive && !transparent && !/glass|led|lens/i.test(mat.name ?? '')) {
      const bc = (pbr.baseColorFactor ?? [1, 1, 1, 1]).slice(0, 3).map((c) => 255 * (c <= 0.0031308 ? 12.92 * c : 1.055 * c ** (1 / 2.4) - 0.055));
      const y = 0.2126 * bc[0] + 0.7152 * bc[1] + 0.0722 * bc[2];
      if (y < MIN_Y_LUMA || y > MAX_Y_LUMA) W(`material "${mat.name ?? mi}" albedo luma ${y.toFixed(0)} outside readable range (#1B222C..#DCE2E8)`);
    }
    if (!pbr.metallicRoughnessTexture && (pbr.metallicFactor ?? 1) > 0.5 && (pbr.roughnessFactor ?? 1) < 0.24 && !/chrome/i.test(mat.name ?? '')) W(`material "${mat.name ?? mi}" metallic with roughness ${pbr.roughnessFactor} < 0.24`);
  }
  r.info.textured = materials.filter(matHasTex).length;

  // --- UV
  for (const nm of meshNodes) {
    const isLed = /^(PORT|STATUS)_LED_/.test(nm.name); const proxy = nm.name === 'PROXY_PICK';
    const mat = materials[nm.mi]; const textured = matHasTex(mat);
    const needsUv = !proxy && !isLed && nm.mode === 4 && (textured || (lodDir === 'LOD0' && /^(GEO_|HMI_SCREEN_|BADGE_PLATE_|STACK_BADGE_PLATE)/.test(nm.name)));
    if (needsUv && !nm.hasUv) noUvMeshes.push(nm.name);
    if (nm.hasUv && /^(HMI_SCREEN_|BADGE_PLATE_|STACK_BADGE_PLATE)/.test(nm.name)) {
      try {
        const uv = readAccessor(json, bin, nm.uvIdx); let mn = [Infinity, Infinity], mx = [-Infinity, -Infinity];
        for (let i = 0; i < uv.count; i++) for (let c = 0; c < 2; c++) { mn[c] = Math.min(mn[c], uv.data[i * 2 + c]); mx[c] = Math.max(mx[c], uv.data[i * 2 + c]); }
        if (mn.some((v) => v < -1e-4) || mx.some((v) => v > 1 + 1e-4)) E(`"${nm.name}" UV outside [0,1]: min ${fmt(mn)} max ${fmt(mx)}`);
        if (mx[0] - mn[0] < 1e-4 || mx[1] - mn[1] < 1e-4) E(`"${nm.name}" has degenerate UV`);
      } catch (e) { E(`"${nm.name}" UV: ${e.message}`); }
    }
  }
  if (noUvMeshes.length) E(`${noUvMeshes.length} mesh(es) missing TEXCOORD_0: ${noUvMeshes.slice(0, 5).join(', ')}${noUvMeshes.length > 5 ? ', ...' : ''}`);

  // --- node-level spec checks (names / extras)
  checkNodes(json, nodes, key, lodDir, E, W, legacy);

  // --- scene extras
  let kind = 'box';
  if (isV3) {
    kind = classify(key, extras);
    r.info.kind = kind;
    checkExtras({ key, rel, extras, lodDir, kind, dims, center, bbox, E, W, r });
  } else { kind = classify(key, extras); }

  // --- budgets
  const b = BUDGETS[kind] ?? BUDGETS.box;
  const tierBudgetTris = lodDir === 'LOD0' ? b[0] : (LOD_TRIS[lodDir][['rack', 'facility', 'building', 'chassis'].includes(kind) ? 'big' : 'device']);
  if (tris > tierBudgetTris) E(`triangles ${tris} > ${lodDir} budget ${tierBudgetTris} (${kind})`);
  const matBudget = lodDir === 'LOD0' ? b[2] : lodDir === 'LOD1' ? 2 : 1;
  if (staticMats.size > matBudget) E(`static materials ${staticMats.size} > ${lodDir} budget ${matBudget} (${kind})`);
  if (ledMats.size > 2) E(`dynamic LED materials ${ledMats.size} > 2 (share per-category dark-state materials)`);
  if (lodDir === 'LOD0') {
    for (const im of imgReports) if (Math.max(im.w, im.h) > b[1]) E(`image #${im.i} is ${im.w}x${im.h} > ${b[1]}px budget (${kind})`);
    const sizeKB = buf.length / 1024;
    if (sizeKB > b[3] * 2) E(`file size ${sizeKB.toFixed(0)} KB > 2x target ${b[3]} KB (${kind})`);
    else if (sizeKB > b[3]) W(`file size ${sizeKB.toFixed(0)} KB above target ${b[3]} KB (${kind})`);
  } else {
    const sizeKB = buf.length / 1024; const cap = lodDir === 'LOD1' ? 200 : 60;
    if (sizeKB > cap * 2) E(`${lodDir} file size ${sizeKB.toFixed(0)} KB is unreasonably large (> ${cap * 2} KB)`);
    else if (sizeKB > cap) W(`${lodDir} file size ${sizeKB.toFixed(0)} KB above ${cap} KB`);
  }
  if (lodDir === 'LOD0' && isV3 && images.length === 0 && kind !== 'connector') W('LOD0 has no embedded PBR textures (spec §4.2 expects BaseColor/ORM/Normal)');

  return { json, extras, dims, center, bbox, isV3, kind, lodDir, key, buf };
}

function walk(dir) { const out = []; for (const e of fs.readdirSync(dir, { withFileTypes: true })) { const p = path.join(dir, e.name); if (e.isDirectory()) out.push(...walk(p)); else out.push(p); } return out; }

// ------------------------------------------------------------------ node naming / extras
function checkNodes(json, nodes, key, lodDir, E, W, legacy) {
  if (legacy) return; // legacy v2 GLBs predate the naming contract; only structural checks apply
  const odd = [];
  const portAnchors = new Set(); const portLeds = new Set();
  const fruKeys = new Set([...fruByKey.keys()]);
  for (const n of nodes) {
    const name = n.name ?? ''; const ex = n.extras ?? {};
    const hasMesh = n.mesh !== undefined;
    if (lodDir === 'LOD0' && hasMesh && !/^(GEO_|PROXY_PICK|HINGE_|DRAWER_|ROT_FAN_|PORT_LED_|STATUS_LED_|HMI_SCREEN_|BADGE_PLATE_|STACK_BADGE_PLATE)/.test(name)) odd.push(name);
    if (/_ANCHOR$/.test(name)) {
      if (lodDir !== 'LOD0') continue;
      if (/^PORT_ANCHOR_/.test(name)) {
        if (!/^PORT_ANCHOR_(FRONT|REAR)_[A-Za-z0-9]+_\d+$/.test(name)) W(`"${name}" does not match PORT_ANCHOR_<FRONT|REAR>_<SLOT>_<PORT>`);
        portAnchors.add(name.replace(/^PORT_ANCHOR_(FRONT|REAR)_/, ''));
        if (ex.component_type !== 'port_anchor') E(`"${name}" extras.component_type must be "port_anchor"`);
        if (!Number.isInteger(ex.port_index)) E(`"${name}" extras.port_index must be an integer`);
        if (!MEDIA.includes(ex.media)) E(`"${name}" extras.media "${ex.media}" not in spec enum`);
        if (!['front', 'rear'].includes(ex.connection_face)) E(`"${name}" extras.connection_face must be front|rear`);
      } else if (/^POWER_INLET_.*_ANCHOR$/.test(name)) {
        if (ex.component_type !== 'power_inlet_anchor') E(`"${name}" extras.component_type must be "power_inlet_anchor"`);
        if (!ex.psu_id) E(`"${name}" extras.psu_id missing`);
        if (!ex.inlet_type) E(`"${name}" extras.inlet_type missing`);
        if (!['front', 'rear'].includes(ex.connection_face)) E(`"${name}" extras.connection_face must be front|rear`);
      } else if (/^STACK_PORT_.*_ANCHOR$/.test(name)) {
        if (ex.component_type !== 'stack_port_anchor') E(`"${name}" extras.component_type must be "stack_port_anchor"`);
        if (!['front', 'rear'].includes(ex.connection_face)) E(`"${name}" extras.connection_face must be front|rear`);
      } else {
        const slotId = name.replace(/_ANCHOR$/, '');
        if (ex.component_type !== 'slot_anchor') { E(`"${name}" extras.component_type must be "slot_anchor"`); continue; }
        if (ex.slot_id !== slotId) E(`"${name}" extras.slot_id "${ex.slot_id}" != "${slotId}"`);
        if (!SLOT_KINDS.includes(ex.slot_kind)) E(`"${name}" extras.slot_kind "${ex.slot_kind}" not in spec enum`);
        if (!['front', 'rear', 'top', 'bottom', 'left', 'right'].includes(ex.connection_face)) E(`"${name}" extras.connection_face must be front|rear|top|bottom|left|right`);
        if (!['horizontal', 'vertical'].includes(ex.orientation)) E(`"${name}" extras.orientation must be horizontal|vertical`);
        if (ex.slot_dims_m !== undefined && !(isVec(ex.slot_dims_m, 3) && ex.slot_dims_m.every((v) => v > 0))) E(`"${name}" extras.slot_dims_m must be 3 positive numbers`);
        if (ex.accepted_fru_types !== undefined && !Array.isArray(ex.accepted_fru_types)) E(`"${name}" extras.accepted_fru_types must be an array`);
        if (fruByKey.size) {
          for (const t of ex.accepted_fru_types ?? []) if (!fruKeys.has(`fru_${t}`)) E(`"${name}" accepts unknown FRU type "${t}" (no fru_${t} in fru_catalog.json)`);
          if (ex.default_fru_key && !fruKeys.has(ex.default_fru_key)) E(`"${name}" default_fru_key "${ex.default_fru_key}" not in fru_catalog.json`);
          if (ex.default_fru_key && ex.accepted_fru_types && !ex.accepted_fru_types.includes(String(ex.default_fru_key).replace(/^fru_/, ''))) E(`"${name}" default_fru_key not within accepted_fru_types`);
        }
      }
    } else if (/^PORT_LED_/.test(name)) {
      portLeds.add(name.replace(/^PORT_LED_/, '').replace(/_[AB]$/, ''));
      if (lodDir === 'LOD0' && ex.component_type !== 'port_led' && ex.component_type !== 'status_led') W(`"${name}" extras.component_type should be "status_led"/"port_led"`);
    } else if (/^STATUS_LED_/.test(name)) {
      if (lodDir === 'LOD0' && ex.component_type !== 'status_led') W(`"${name}" extras.component_type should be "status_led"`);
      if (lodDir === 'LOD0' && /^STATUS_LED_(PWR|FAN|DISK)_/.test(name) && !ex.module_id) W(`"${name}" extras.module_id missing (per-module fault binding)`);
    } else if (/^DRAWER_/.test(name)) {
      if (!(isNum(ex.maxPullM) && ex.maxPullM > 0)) E(`"${name}" extras.maxPullM must be a positive number`);
    }
  }
  if (odd.length) W(`${odd.length} mesh node(s) without a spec prefix (GEO_/PROXY_PICK/HINGE_/DRAWER_/ROT_FAN_/..LED../HMI_SCREEN_/BADGE_PLATE_): ${odd.slice(0, 4).join(', ')}${odd.length > 4 ? ', ...' : ''}`);
  if (portLeds.size && portAnchors.size) {
    const missing = [...portLeds].filter((p) => !portAnchors.has(p));
    if (missing.length) W(`${missing.length} PORT_LED_* without matching PORT_ANCHOR_*: ${missing.slice(0, 4).join(', ')}`);
  }
}

function checkExtras({ key, rel, extras, lodDir, kind, dims, center, bbox, E, W, r }) {
  const need = lodDir === 'LOD0' ? REQUIRED_SCENE_EXTRAS : MIN_SCENE_EXTRAS_LOD;
  for (const k of need) if (extras[k] === undefined || extras[k] === null && !['heightU'].includes(k)) E(`scene extras missing "${k}"`);
  if (extras.assetKey !== undefined && extras.assetKey !== key) E(`extras.assetKey "${extras.assetKey}" != filename stem "${key}"`);
  if (extras.lodTier !== undefined && extras.lodTier !== lodDir) E(`extras.lodTier "${extras.lodTier}" != expected ${lodDir} for ${rel}`);
  if (lodDir === 'LOD0' && typeof extras.assetVersion === 'string' && !extras.assetVersion.trim()) E('extras.assetVersion is empty');
  if (extras.assetKey && !/^[a-z0-9_]+$/.test(extras.assetKey)) E(`assetKey "${extras.assetKey}" must be lowercase snake_case`);
  if (extras.mountReference !== undefined && !MOUNT_REFS.includes(extras.mountReference)) E(`mountReference "${extras.mountReference}" not in ${MOUNT_REFS.join('|')}`);
  if (extras.widthClass !== undefined && !WIDTH_CLASSES.includes(extras.widthClass)) E(`widthClass "${extras.widthClass}" not in ${WIDTH_CLASSES.join('|')}`);
  if (extras.airflowDirection !== undefined && !AIRFLOWS.includes(extras.airflowDirection)) E(`airflowDirection "${extras.airflowDirection}" not in ${AIRFLOWS.join('|')}`);
  if (extras.dimensionStatus !== undefined && !DIM_STATUS.includes(extras.dimensionStatus)) E(`dimensionStatus "${extras.dimensionStatus}" unknown`);
  if (extras.heightU !== undefined && extras.heightU !== null && !(isNum(extras.heightU) && extras.heightU >= 0)) E('heightU must be a non-negative number or null');
  if (extras.floorOffsetY !== undefined && !isNum(extras.floorOffsetY)) E('floorOffsetY must be a finite number');
  if (extras.railFaceZ !== undefined && !isNum(extras.railFaceZ)) E('railFaceZ must be a finite number');
  if (extras.railFaceZ !== undefined && ['front_rail', 'rear_rail', 'center_full_depth'].includes(extras.mountReference) && !near(extras.railFaceZ, 0.42, 1e-6)) E(`railFaceZ ${extras.railFaceZ} != 0.420`);
  if (extras.dimensionsM !== undefined && !(isVec(extras.dimensionsM, 3) && extras.dimensionsM.every((v) => v > 0))) E('dimensionsM must be [w,h,d] positive numbers');
  if (extras.rackvisionSilkscreen !== undefined && !isVec(extras.rackvisionSilkscreen, 5)) E('rackvisionSilkscreen must be 5 finite numbers');
  const hostKind = ['box', 'chassis', 'server'].includes(kind);
  if (lodDir === 'LOD0' && hostKind) {
    const fz = extras.focusZones;
    if (!fz || typeof fz !== 'object' || !Object.keys(fz).length) E('focusZones missing/empty (leds/ports/uplinks/psu macro targets)');
    else for (const [zn, z] of Object.entries(fz)) {
      if (!['leds', 'ports', 'uplinks', 'psu'].includes(zn)) W(`focusZones.${zn} is not a spec zone (leds|ports|uplinks|psu)`);
      if (!isVec(z?.center, 3)) E(`focusZones.${zn}.center must be [x,y,z]`);
      if (!['front', 'rear'].includes(z?.face)) E(`focusZones.${zn}.face must be front|rear`);
      if (!(isNum(z?.distanceM) && z.distanceM > 0)) E(`focusZones.${zn}.distanceM must be > 0`);
    }
  }
  if (!dims) return;
  // bbox vs dimensionsM (+-1 mm)
  if (isVec(extras.dimensionsM, 3)) {
    ['width(x)', 'height(y)', 'depth(z)'].forEach((ax, i) => { if (!near(dims[i], extras.dimensionsM[i])) E(`bbox ${ax} ${dims[i].toFixed(4)} m != extras.dimensionsM ${extras.dimensionsM[i]} (+-1 mm)`); });
  }
  const mr = extras.mountReference;
  const [minX, minY, minZ] = bbox.min; const [maxX, maxY, maxZ] = bbox.max;
  // device nominal height
  if (hostKind && isNum(extras.heightU) && extras.heightU >= 1 && Number.isInteger(extras.heightU) && ['front_rail', 'rear_rail', 'center_full_depth'].includes(mr)) {
    const nominal = extras.heightU * U - 0.0009;
    if (!near(dims[1], nominal)) E(`bbox height ${dims[1].toFixed(5)} m != ${extras.heightU}U nominal ${nominal.toFixed(5)} m (heightU*0.04445-0.0009)`);
  }
  if (extras.widthClass === 'full_19in' && dims[0] > 0.4826 + TOL) E(`full_19in width ${dims[0].toFixed(4)} m exceeds 0.4826 m ear width`);
  if (extras.widthClass === 'half_width' && dims[0] > 0.215 + TOL) E(`half_width width ${dims[0].toFixed(4)} m exceeds 0.215 m`);
  // origin / mount reference
  const c = center;
  switch (mr) {
    case 'rack_u1_floor':
      if (!near(minY, extras.floorOffsetY ?? 0)) E(`rack_u1_floor: bbox minY ${minY.toFixed(4)} != floorOffsetY ${extras.floorOffsetY} (casters/feet must reach floorOffsetY)`);
      if ((extras.floorOffsetY ?? 0) > 0) E('rack_u1_floor: floorOffsetY must be <= 0 (feet below U1 plane)');
      if (isNum(extras.heightU) && maxY - 0 < extras.heightU * U - TOL) E(`rack_u1_floor: top ${maxY.toFixed(4)} m below ${extras.heightU}U rail height ${(extras.heightU * U).toFixed(4)} m`);
      if (Math.abs(c[0]) > 0.005) E(`rack_u1_floor: bbox centre X ${c[0].toFixed(4)} not centred (+-5 mm)`);
      if (Math.abs(c[2]) > 0.05) E(`rack_u1_floor: bbox centre Z ${c[2].toFixed(4)} not centred (+-50 mm)`);
      break;
    case 'center_full_depth':
      for (const [i, ax] of ['X', 'Y', 'Z'].entries()) if (Math.abs(c[i]) > 0.002) E(`center_full_depth: bbox centre ${ax} ${c[i].toFixed(4)} not at origin (+-2 mm)`);
      break;
    case 'front_rail':
      if (maxZ < 0.42 - TOL || maxZ > 0.448) E(`front_rail: front face maxZ ${maxZ.toFixed(4)} outside [0.419, 0.448] (ears at +0.420, faceplate up to +0.447)`);
      if (minZ >= 0.42 - TOL) E('front_rail: body must extend towards -Z (into the rack) from the +0.420 rail plane');
      if (Math.abs(c[0]) > 0.002) E(`front_rail: bbox centre X ${c[0].toFixed(4)} not centred (+-2 mm)`);
      if (Math.abs(c[1]) > 0.002) E(`front_rail: bbox centre Y ${c[1].toFixed(4)} not centred (+-2 mm)`);
      break;
    case 'rear_rail':
      if (minZ > -0.42 + TOL || minZ < -0.448) E(`rear_rail: rear face minZ ${minZ.toFixed(4)} outside [-0.448, -0.419]`);
      if (maxZ <= -0.42 + TOL) E('rear_rail: body must extend towards +Z (into the rack) from the -0.420 rail plane');
      if (Math.abs(c[0]) > 0.002 || Math.abs(c[1]) > 0.002) E(`rear_rail: bbox centre X/Y ${c[0].toFixed(4)}/${c[1].toFixed(4)} not centred (+-2 mm)`);
      break;
    case 'floor':
      if (!near(minY, 0)) E(`floor: bbox minY ${minY.toFixed(4)} != 0`);
      if (Math.abs(c[0]) > 0.005 || Math.abs(c[2]) > 0.005) E(`floor: bbox centre X/Z ${c[0].toFixed(4)}/${c[2].toFixed(4)} not centred on footprint (+-5 mm)`);
      break;
    case 'wall':
      if (!near(minZ, 0)) E(`wall: back face minZ ${minZ.toFixed(4)} != 0`);
      if (Math.abs(c[0]) > 0.005 || Math.abs(c[1]) > 0.005) E(`wall: bbox centre X/Y ${c[0].toFixed(4)}/${c[1].toFixed(4)} not centred (+-5 mm)`);
      break;
    case 'anchor_origin':
      if (minX > TOL || maxX < -TOL || minY > TOL || maxY < -TOL) E(`anchor_origin: origin (0,0) not inside FRU X/Y extent x[${minX.toFixed(3)},${maxX.toFixed(3)}] y[${minY.toFixed(3)},${maxY.toFixed(3)}]`);
      if (maxZ < -TOL || maxZ > 0.06) E(`anchor_origin: front panel maxZ ${maxZ.toFixed(4)} should be on/just past the lock plane Z=0 (<= 0.06)`);
      if (minZ >= 0) E('anchor_origin: module body must extend behind the lock plane (-Z)');
      break;
    default: break;
  }
  if (mr !== 'rack_u1_floor' && mr !== 'floor' && isNum(extras.floorOffsetY) && Math.abs(extras.floorOffsetY) > 1e-9) E(`floorOffsetY ${extras.floorOffsetY} must be 0 for mountReference ${mr}`);
  if (mr === 'floor' && isNum(extras.floorOffsetY) && Math.abs(extras.floorOffsetY) > 1e-9) E(`floorOffsetY ${extras.floorOffsetY} must be 0 for mountReference floor`);
  // registry cross-check (LOD0 only)
  if (lodDir === 'LOD0' && registry) {
    const e = regByKey.get(key); const f = fruByKey.get(key);
    if (e) {
      const pairs = [['mount_reference', 'mountReference'], ['floor_offset_y', 'floorOffsetY'], ['width_class', 'widthClass'], ['airflow_direction', 'airflowDirection']];
      for (const [rk, ek] of pairs) if (e[rk] !== undefined && e[rk] !== null && extras[ek] !== undefined && e[rk] !== extras[ek]) E(`registry ${rk}=${JSON.stringify(e[rk])} != GLB extras.${ek}=${JSON.stringify(extras[ek])} (run sync --from-glb or fix extras)`);
      if (e.mount_reference === undefined) W('registry entry has no v3.1 fields (run sync-rackvision-v3-manifest.mjs)');
      if (e.height_u != null && isNum(extras.heightU) && e.height_u !== extras.heightU) E(`registry height_u ${e.height_u} != extras.heightU ${extras.heightU}`);
      if (e.asset_version && e.asset_version !== undefined) r.info.registryVersion = e.asset_version;
    } else if (f) {
      if (f.mount_reference && f.mount_reference !== extras.mountReference) E(`fru_catalog mount_reference ${f.mount_reference} != GLB ${extras.mountReference}`);
    } else if (!flags.has('no-registry-check')) W(`no asset_registry.json / fru_catalog.json entry for "${key}"`);
  }
}

// ------------------------------------------------------------------ file selection
const globToRe = (g) => new RegExp('^' + g.replace(/\\/g, '/').split('/').pop().replace(/\.glb$/i, '').replace(/[.+^${}()|[\]\\]/g, '\\$&').replace(/\*/g, '.*').replace(/\?/g, '.') + '$');
const rel = (p) => path.relative(opts.publicDir, p).replace(/\\/g, '/');
const listGlb = (dir) => (fs.existsSync(dir) ? fs.readdirSync(dir).filter((f) => f.endsWith('.glb')).sort().map((f) => path.join(dir, f)) : []);
if (!fs.existsSync(opts.publicDir)) { console.error(`public dir not found: ${opts.publicDir}`); process.exit(2); }
let targets = []; // absolute file paths
if (opts.assets.length) {
  const top = listGlb(opts.publicDir);
  for (const pat of opts.assets) {
    const re = globToRe(pat);
    const hits = top.filter((f) => re.test(path.basename(f, '.glb')));
    if (!hits.length) globalIssues.push({ sev: 'error', msg: `--assets "${pat}" matches no GLB in ${path.relative(ROOT, opts.publicDir)}` });
    targets.push(...hits);
  }
  targets = [...new Set(targets)];
  for (const f of [...targets]) for (const t of ['lod1', 'lod2']) { const l = path.join(opts.publicDir, t, path.basename(f)); if (fs.existsSync(l)) targets.push(l); }
} else {
  targets = [...listGlb(opts.publicDir), ...listGlb(path.join(opts.publicDir, 'lod1')), ...listGlb(path.join(opts.publicDir, 'lod2'))];
}

// ------------------------------------------------------------------ run
const lod0Info = new Map();
const sorted = [...targets].sort((a, b) => (dirOfLod(rel(a)) === 'LOD0' ? 0 : 1) - (dirOfLod(rel(b)) === 'LOD0' ? 0 : 1));
for (const file of sorted) {
  const relp = rel(file); const r = newResult(relp);
  let out = null;
  try { out = validateGlb(file, relp, r); } catch (e) { err(r, `validator crashed: ${e.stack?.split('\n')[0] ?? e.message}`); }
  if (!out) continue;
  const key = out.key;
  if (out.lodDir === 'LOD0') lod0Info.set(key, out);
  else {
    const base = lod0Info.get(key);
    if (!base) wrn(r, `no LOD0 GLB in scope to compare LOD dimensions`);
    else if (out.isV3 && base.dims && out.dims) {
      out.dims.forEach((d, i) => { if (!near(d, base.dims[i], 0.0025)) err(r, `${out.lodDir} bbox ${['x', 'y', 'z'][i]} ${d.toFixed(4)} differs from LOD0 ${base.dims[i].toFixed(4)} (> 2.5 mm): silhouette must match`); });
    }
  }
  // lod / thumbnail presence for v3.1 hosts (LOD0 only)
  if (out.lodDir === 'LOD0' && out.isV3) {
    const hostLike = ['rack', 'box', 'chassis', 'server', 'facility', 'building'].includes(out.kind);
    if (hostLike) for (const t of ['lod1', 'lod2']) if (!fs.existsSync(path.join(opts.publicDir, t, `${key}.glb`))) (flags.has('allow-missing-lods') ? wrn : err)(r, `missing ${t}/${key}.glb`);
    if (out.kind !== 'fru' && out.kind !== 'caddy' && out.kind !== 'connector') {
      for (const s of ['front', 'rear', 'thumb']) {
        const tf = path.join(opts.publicDir, 'thumbnails', `${key}_${s}.webp`);
        if (!fs.existsSync(tf)) { (flags.has('allow-missing-images') ? wrn : err)(r, `missing thumbnails/${key}_${s}.webp`); continue; }
        const info = imageInfo(fs.readFileSync(tf));
        if (!info || info.mime !== 'image/webp') err(r, `thumbnails/${key}_${s}.webp is not a valid WebP`);
        else if (s === 'thumb' && (info.w !== 512 || info.h !== 512)) err(r, `thumbnails/${key}_thumb.webp is ${info.w}x${info.h}, expected 512x512`);
      }
    }
    // registry asset_version freshness (cache-busting)
    const ent = regByKey.get(key) ?? fruByKey.get(key);
    if (ent && ent.asset_version) {
      const parts = [out.buf]; for (const t of ['lod1', 'lod2']) { const p = path.join(opts.publicDir, t, `${key}.glb`); if (fs.existsSync(p)) parts.push(fs.readFileSync(p)); }
      const h = crypto.createHash('sha1'); parts.forEach((p) => h.update(p));
      if (h.digest('hex').slice(0, 8) !== ent.asset_version) err(r, `registry asset_version ${ent.asset_version} is stale (GLB bytes changed) - run sync-rackvision-v3-manifest.mjs`);
    } else if (ent && out.isV3) wrn(r, 'registry/FRU asset_version is null - run sync-rackvision-v3-manifest.mjs');
  }
}

// ------------------------------------------------------------------ library-level checks
const libFiles = walk(opts.publicDir).filter((f) => !rel(f).split('/').includes('campus-trees'));
const libBytes = libFiles.reduce((s, f) => s + fs.statSync(f).size, 0);
const glbBytes = libFiles.filter((f) => f.endsWith('.glb')).reduce((s, f) => s + fs.statSync(f).size, 0);
const library = { files: libFiles.length, totalMB: +(libBytes / 1048576).toFixed(2), glbMB: +(glbBytes / 1048576).toFixed(2), limitMB: opts.maxLibraryMb, glbCount: libFiles.filter((f) => f.endsWith('.glb')).length };
if (libBytes > opts.maxLibraryMb * 1048576) globalIssues.push({ sev: 'error', msg: `library size ${library.totalMB} MB exceeds ${opts.maxLibraryMb} MB (public/assets/3d excl. campus-trees)` });

const parity = { checked: 0, mismatched: 0, missingMirror: 0, orphanMirror: 0 };
if (!flags.has('no-parity')) {
  const buildHas = fs.existsSync(opts.buildDir);
  for (const res of results) {
    if (res.file.includes('thumbnails')) continue;
    const pub = path.join(opts.publicDir, res.file); const mir = path.join(opts.buildDir, res.file);
    const note = (m) => (res.legacy && flags.has('report-legacy') ? res.warnings.push(`legacy: ${m}`) : res.errors.push(m));
    if (!buildHas || !fs.existsSync(mir)) { parity.missingMirror++; note(`parity: ${path.relative(ROOT, mir)} missing (assets/build/glb must mirror public/assets/3d byte-for-byte)`); continue; }
    parity.checked++;
    const a = crypto.createHash('sha256').update(fs.readFileSync(pub)).digest('hex'); const b = crypto.createHash('sha256').update(fs.readFileSync(mir)).digest('hex');
    if (a !== b) { parity.mismatched++; note(`parity: assets/build/glb/${res.file} differs from public/assets/3d/${res.file} (sha256 ${b.slice(0, 8)} vs ${a.slice(0, 8)})`); }
  }
  if (!opts.assets.length && buildHas) {
    const inPublic = new Set(results.map((x) => x.file));
    for (const m of [...listGlb(opts.buildDir), ...listGlb(path.join(opts.buildDir, 'lod1')), ...listGlb(path.join(opts.buildDir, 'lod2'))]) {
      const rp = path.relative(opts.buildDir, m).replace(/\\/g, '/');
      if (!inPublic.has(rp)) { parity.orphanMirror++; globalIssues.push({ sev: 'error', msg: `parity: assets/build/glb/${rp} has no counterpart in public/assets/3d` }); }
    }
  }
}

// ------------------------------------------------------------------ report
let failed = 0; let legacyCount = 0; let okCount = 0;
for (const r of results) {
  r.status = r.errors.length ? 'FAIL' : r.legacy ? 'LEGACY' : 'OK';
  if (r.status === 'FAIL') failed++; else if (r.status === 'LEGACY') legacyCount++; else okCount++;
}
const gErrors = globalIssues.filter((g) => g.sev === 'error').length;
const summary = { files: results.length, ok: okCount, legacy: legacyCount, failed, globalErrors: gErrors, library, parity, mode: opts.assets.length ? 'assets' : 'library', reportLegacy: flags.has('report-legacy') };
if (flags.has('json')) {
  console.log(JSON.stringify({ summary, globalIssues, results }, null, 2));
} else {
  for (const r of results) {
    const i = r.info;
    console.log(`${r.status.padEnd(6)} ${r.file.padEnd(52)} ${String(i.tris ?? '?').padStart(6)} tris ${(i.sizeBytes / 1024 || 0).toFixed(1).padStart(7)} KiB mats ${i.staticMaterials ?? '?'}+${i.ledMaterials ?? '?'}led${i.kind ? ' [' + i.kind + ']' : ''}`);
    for (const e of r.errors) console.log(`         ERROR ${e}`);
    if (r.status !== 'LEGACY' || !flags.has('report-legacy')) for (const w of r.warnings) console.log(`         warn  ${w}`);
  }
  if (flags.has('report-legacy') && legacyCount) {
    const agg = new Map();
    for (const r of results.filter((x) => x.legacy)) for (const w of r.warnings) { const k = w.replace(/"[^"]*"/g, '"…"').replace(/[\d.]+/g, '#'); agg.set(k, (agg.get(k) ?? 0) + 1); }
    console.log(`\nLEGACY v2 GLBs (${legacyCount}) - what v3.1 enforcement would flag (informational, does not fail the run):`);
    for (const [k, n] of [...agg].sort((a, b) => b[1] - a[1]).slice(0, 25)) console.log(`  ${String(n).padStart(3)}x ${k}`);
  }
  for (const g of globalIssues) console.log(`${g.sev.toUpperCase()} ${g.msg}`);
  console.log(`\nlibrary: ${library.glbCount} GLB, ${library.totalMB} MB total (${library.glbMB} MB GLB) / limit ${library.limitMB} MB; parity checked=${parity.checked} mismatched=${parity.mismatched} missing-mirror=${parity.missingMirror}`);
  console.log(`summary: ${summary.files} files, ok=${okCount} legacy=${legacyCount} failed=${failed} globalErrors=${gErrors} -> ${failed || gErrors ? 'FAIL' : 'PASS'}`);
}
process.exit(failed || gErrors ? 1 : 0);
