#!/usr/bin/env node
/**
 * Sync built RackVision v3.1 GLBs (public/assets/3d) into assets/catalog/asset_registry.json and
 * assets/catalog/fru_catalog.json.
 *
 *   node scripts/sync-rackvision-v3-manifest.mjs [--assets <glob,list>] [--approve] [--from-glb]
 *                                                [--seed] [--dry-run] [--check] [--json]
 *
 * - Only GLBs whose scenes[0].extras.nexoraAssetSpec === "3.1" are processed; legacy v2 GLBs are never touched.
 * - asset_version = sha1(LOD0 bytes [+ lod1 bytes] [+ lod2 bytes]) first 8 hex chars (cache-busting `?v=`).
 * - Detects lod1/<key>.glb, lod2/<key>.glb and thumbnails/<key>_{front,rear,thumb}.webp.
 * - asset_registry.json is patched *textually* (CRLF + Python-style `442.0` floats are preserved), only inside the
 *   entry of each synced asset; every other entry stays byte-identical. v3.1 fields always form the tail of an entry.
 * - Static fields (mount_reference, floor_offset_y, width_class, airflow_direction, ...) keep the registry value
 *   unless --from-glb is given (then the GLB extras win). Disagreements are reported either way.
 * - --seed writes the curated Phase 1 static fields for the hero assets (null dynamic fields) without needing GLBs.
 * - --approve flips synced draft entries / FRUs to status=approved + render_strategy=glb.
 */
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const V3_KEYS = [
  'asset_version', 'mount_reference', 'floor_offset_y', 'width_class', 'airflow_direction',
  'slot_schema_version', 'accepted_fru_keys', 'lod_paths', 'front_image_path', 'rear_image_path',
];

// Curated Phase 1 static metadata (values mirror the extras emitted by scripts/blender; verify with --from-glb).
const HERO_SEED = {
  rack_42u_600x1000: { mount_reference: 'rack_u1_floor', floor_offset_y: -0.108, width_class: 'rack_600', airflow_direction: 'none', slot_schema_version: null, accepted_fru_keys: [] },
  cisco_catalyst_9300_24p: { mount_reference: 'front_rail', floor_offset_y: 0.0, width_class: 'full_19in', airflow_direction: 'front_to_back', slot_schema_version: '3.1', accepted_fru_keys: ['fru_cisco_nm8x', 'fru_cisco_nm_blank'] },
  h3c_s6850_family: { mount_reference: 'front_rail', floor_offset_y: 0.0, width_class: 'full_19in', airflow_direction: 'front_to_back', slot_schema_version: null, accepted_fru_keys: [] },
  cisco_catalyst_9407r_chassis_10u: { mount_reference: 'front_rail', floor_offset_y: 0.0, width_class: 'full_19in', airflow_direction: 'side_to_side', slot_schema_version: '3.1', accepted_fru_keys: ['fru_cisco_c9400_sup', 'fru_cisco_c9400_lc48ux', 'fru_cisco_c9400_lc48s', 'fru_cisco_c9400_lc36cq', 'fru_cisco_c9400_blank', 'fru_cisco_c9400_psu'] },
};

// ------------------------------------------------------------------ args
const argv = process.argv.slice(2);
const flags = new Set();
const opts = { assets: [], publicDir: path.join(ROOT, 'public/assets/3d'), catalogDir: path.join(ROOT, 'assets/catalog') };
for (let i = 0; i < argv.length; i++) {
  const a = argv[i];
  if (a === '--assets') { while (argv[i + 1] && !argv[i + 1].startsWith('--')) opts.assets.push(...argv[++i].split(',').filter(Boolean)); }
  else if (a === '--public-dir') opts.publicDir = path.resolve(argv[++i]);
  else if (a === '--catalog-dir') opts.catalogDir = path.resolve(argv[++i]);
  else if (a.startsWith('--')) flags.add(a.slice(2));
  else { console.error(`Unknown argument: ${a}`); process.exit(2); }
}
for (const f of flags) if (!['approve', 'from-glb', 'seed', 'dry-run', 'check', 'json', 'help'].includes(f)) { console.error(`Unknown flag --${f}`); process.exit(2); }
if (flags.has('help')) { console.log(fs.readFileSync(fileURLToPath(import.meta.url), 'utf8').split('*/')[0]); process.exit(0); }

const REG_PATH = path.join(opts.catalogDir, 'asset_registry.json');
const FRU_PATH = path.join(opts.catalogDir, 'fru_catalog.json');
const report = { synced: [], unchanged: [], unregistered: [], legacy_skipped: 0, warnings: [], errors: [] };
const warn = (m) => report.warnings.push(m);

// ------------------------------------------------------------------ helpers
const globToRe = (g) => new RegExp('^' + g.replace(/\\/g, '/').split('/').pop().replace(/\.glb$/i, '').replace(/[.+^${}()|[\]\\]/g, '\\$&').replace(/\*/g, '.*').replace(/\?/g, '.') + '$');
const matchers = opts.assets.map(globToRe);
const wanted = (key) => matchers.length === 0 || matchers.some((re) => re.test(key));
const sha1 = (bufs) => { const h = crypto.createHash('sha1'); for (const b of bufs) h.update(b); return h.digest('hex'); };

function readGlbJson(file) {
  const buf = fs.readFileSync(file);
  if (buf.length < 20 || buf.readUInt32LE(0) !== 0x46546c67) throw new Error('not a GLB');
  const len = buf.readUInt32LE(12);
  const type = buf.readUInt32LE(16);
  if (type !== 0x4e4f534a) throw new Error('first chunk is not JSON');
  return { json: JSON.parse(buf.subarray(20, 20 + len).toString('utf8')), buf };
}
const sceneExtras = (json) => json.scenes?.[json.scene ?? 0]?.extras ?? null;
const exists = (p) => fs.existsSync(p) && fs.statSync(p).isFile();

function describeGlb(key) {
  const lod0 = path.join(opts.publicDir, `${key}.glb`);
  const { json, buf } = readGlbJson(lod0);
  const extras = sceneExtras(json);
  if (!extras || extras.nexoraAssetSpec !== '3.1') return null;
  const parts = [buf];
  const lod_paths = { lod1: null, lod2: null };
  for (const tier of ['lod1', 'lod2']) {
    const f = path.join(opts.publicDir, tier, `${key}.glb`);
    if (exists(f)) { parts.push(fs.readFileSync(f)); lod_paths[tier] = `/assets/3d/${tier}/${key}.glb`; }
  }
  const img = (suffix) => (exists(path.join(opts.publicDir, 'thumbnails', `${key}_${suffix}.webp`)) ? `/assets/3d/thumbnails/${key}_${suffix}.webp` : null);
  const slotTypes = new Set();
  for (const n of json.nodes ?? []) {
    if (n.extras?.component_type === 'slot_anchor') for (const t of n.extras.accepted_fru_types ?? []) slotTypes.add(`fru_${t}`);
  }
  return {
    extras,
    asset_version: sha1(parts).slice(0, 8),
    lod_paths,
    thumbnail_path: img('thumb'),
    front_image_path: img('front'),
    rear_image_path: img('rear'),
    lod: ['LOD0', ...(lod_paths.lod1 ? ['LOD1'] : []), ...(lod_paths.lod2 ? ['LOD2'] : [])],
    version: String(extras.assetVersion ?? '').split('-')[0] || null,
    glb_slot_fru_keys: [...slotTypes],
  };
}

// ------------------------------------------------------------------ asset_registry.json textual patcher
const REG_RAW = fs.readFileSync(REG_PATH, 'utf8');
const EOL = REG_RAW.includes('\r\n') ? '\r\n' : '\n';
let regLines = REG_RAW.split(EOL);
const regParsed = JSON.parse(REG_RAW);

function entryRange(lines, key) {
  const needle = `    "asset_key": ${JSON.stringify(key)},`;
  const at = lines.findIndex((l) => l === needle);
  if (at < 0) return null;
  let s = at; while (s >= 0 && lines[s] !== '  {') s--;
  let e = at; while (e < lines.length && !/^  \},?$/.test(lines[e])) e++;
  return { s, e }; // lines[s]='  {', lines[e]='  }' or '  },'
}
const ser = (name, value) => {
  const body = JSON.stringify(value, null, 2).split('\n').map((l, i) => (i === 0 ? l : '    ' + l)).join(EOL);
  return `    "${name}": ${body}`;
};

function patchRegistryEntry(key, scalars, v3) {
  const r = entryRange(regLines, key);
  if (!r) throw new Error(`registry entry not found: ${key}`);
  let body = regLines.slice(r.s + 1, r.e);
  // drop the previous v3 tail
  const firstV3 = body.findIndex((l) => V3_KEYS.some((k) => l.startsWith(`    "${k}":`)));
  if (firstV3 >= 0) body = body.slice(0, firstV3);
  // in-place scalar / lod rewrites of pre-existing keys
  for (const [name, value] of Object.entries(scalars)) {
    if (name === 'lod') {
      const a = body.findIndex((l) => l.startsWith('    "lod": ['));
      if (a < 0) continue;
      let b = a; while (!/^    \],?$/.test(body[b])) b++;
      const comma = body[b].endsWith(',') ? ',' : '';
      body.splice(a, b - a + 1, `    "lod": [`, ...value.map((v, i) => `      ${JSON.stringify(v)}${i < value.length - 1 ? ',' : ''}`), `    ]${comma}`);
    } else {
      const i = body.findIndex((l) => l.startsWith(`    "${name}":`));
      if (i < 0) { warn(`${key}: no existing "${name}" line to update`); continue; }
      body[i] = `    "${name}": ${JSON.stringify(value)}${body[i].endsWith(',') ? ',' : ''}`;
    }
  }
  body = body.map((l, i) => (i === body.length - 1 && !l.endsWith(',') && l !== '' ? l + ',' : l));
  const tail = V3_KEYS.map((k, i) => ser(k, v3[k]) + (i < V3_KEYS.length - 1 ? ',' : ''));
  regLines = [...regLines.slice(0, r.s + 1), ...body, ...tail, ...regLines.slice(r.e)];
}

// ------------------------------------------------------------------ main
const frCat = exists(FRU_PATH) ? JSON.parse(fs.readFileSync(FRU_PATH, 'utf8')) : null;
const fruByKey = new Map((frCat?.frus ?? []).map((f) => [f.fru_key, f]));
const regByKey = new Map(regParsed.map((e) => [e.asset_key, e]));
let fruDirty = false;

function buildV3(existing, staticSeed, dyn, key) {
  const ex = dyn?.extras ?? {};
  const fromGlb = dyn ? {
    mount_reference: ex.mountReference ?? null,
    floor_offset_y: typeof ex.floorOffsetY === 'number' ? ex.floorOffsetY : null,
    width_class: ex.widthClass ?? null,
    airflow_direction: ex.airflowDirection ?? null,
  } : {};
  const out = {};
  for (const k of ['mount_reference', 'floor_offset_y', 'width_class', 'airflow_direction']) {
    const cur = existing[k] !== undefined ? existing[k] : staticSeed?.[k];
    const glb = fromGlb[k];
    if (dyn && cur != null && glb != null && cur !== glb) warn(`${key}: ${k} registry=${JSON.stringify(cur)} but GLB extras=${JSON.stringify(glb)}${flags.has('from-glb') ? ' (GLB wins)' : ' (registry kept; use --from-glb to adopt GLB)'}`);
    out[k] = flags.has('from-glb') && glb != null ? glb : (cur !== undefined ? cur : (glb ?? null));
  }
  const slotSchema = existing.slot_schema_version !== undefined ? existing.slot_schema_version : (staticSeed?.slot_schema_version !== undefined ? staticSeed.slot_schema_version : (dyn && dyn.glb_slot_fru_keys.length ? '3.1' : null));
  const accepted = existing.accepted_fru_keys ?? staticSeed?.accepted_fru_keys ?? dyn?.glb_slot_fru_keys ?? [];
  if (dyn && dyn.glb_slot_fru_keys.length) {
    const missing = dyn.glb_slot_fru_keys.filter((k) => !accepted.includes(k));
    if (missing.length) warn(`${key}: GLB slot anchors accept FRUs not listed in accepted_fru_keys: ${missing.join(', ')}`);
  }
  const keys = ['asset_version', 'lod_paths', 'front_image_path', 'rear_image_path'];
  const dynOut = {
    asset_version: dyn ? dyn.asset_version : (existing.asset_version ?? null),
    lod_paths: dyn ? dyn.lod_paths : (existing.lod_paths ?? { lod1: null, lod2: null }),
    front_image_path: dyn ? dyn.front_image_path : (existing.front_image_path ?? null),
    rear_image_path: dyn ? dyn.rear_image_path : (existing.rear_image_path ?? null),
  };
  void keys;
  return { ...out, slot_schema_version: slotSchema, accepted_fru_keys: accepted, ...dynOut };
}

const glbKeys = fs.existsSync(opts.publicDir)
  ? fs.readdirSync(opts.publicDir).filter((f) => f.endsWith('.glb')).map((f) => f.slice(0, -4)).filter(wanted).sort()
  : [];

for (const key of glbKeys) {
  let d;
  try { d = describeGlb(key); } catch (e) { report.errors.push(`${key}.glb: ${e.message}`); continue; }
  if (!d) { report.legacy_skipped++; continue; }
  if (d.extras.assetKey && d.extras.assetKey !== key) warn(`${key}: extras.assetKey=${d.extras.assetKey} does not match filename`);
  const entry = regByKey.get(key);
  const fru = fruByKey.get(key);
  if (entry) {
    const before = regLines.join(EOL);
    const existing = Object.fromEntries(V3_KEYS.filter((k) => k in entry).map((k) => [k, entry[k]]));
    const v3 = buildV3(existing, HERO_SEED[key], d, key);
    const scalars = { thumbnail_path: d.thumbnail_path, lod: d.lod };
    if (d.version) scalars.version = d.version;
    if (entry.height_u == null && typeof d.extras.heightU === 'number' && Number.isFinite(d.extras.heightU)) {
      scalars.height_u = d.extras.heightU;
    }
    if (flags.has('approve') && entry.status !== 'approved') { scalars.status = 'approved'; scalars.render_strategy = 'glb'; }
    patchRegistryEntry(key, scalars, v3);
    (regLines.join(EOL) === before ? report.unchanged : report.synced).push({ key, kind: 'asset', asset_version: d.asset_version, lod: d.lod, thumbnail: !!d.thumbnail_path });
  } else if (fru) {
    const next = { ...fru };
    Object.assign(next, { asset_version: d.asset_version, lod: d.lod, lod_paths: d.lod_paths, thumbnail_path: d.thumbnail_path, front_image_path: d.front_image_path, rear_image_path: d.rear_image_path });
    if (d.version) next.version = d.version;
    if (flags.has('approve')) Object.assign(next, { status: 'approved', render_strategy: 'glb', skeleton: false });
    if (d.extras.mountReference && d.extras.mountReference !== fru.mount_reference) warn(`${key}: mount_reference catalog=${fru.mount_reference} GLB=${d.extras.mountReference}`);
    const changed = JSON.stringify(next) !== JSON.stringify(fru);
    if (changed) { Object.assign(fru, next); fruDirty = true; }
    (changed ? report.synced : report.unchanged).push({ key, kind: 'fru', asset_version: d.asset_version, lod: d.lod, thumbnail: !!d.thumbnail_path });
  } else {
    report.unregistered.push(key);
  }
}

if (flags.has('seed')) {
  for (const [key, seed] of Object.entries(HERO_SEED)) {
    if (!wanted(key)) continue;
    const entry = regByKey.get(key);
    if (!entry) { report.errors.push(`seed: ${key} missing from asset_registry.json`); continue; }
    if (report.synced.some((s) => s.key === key) || report.unchanged.some((s) => s.key === key)) continue; // already synced from GLB
    const before = regLines.join(EOL);
    const existing = Object.fromEntries(V3_KEYS.filter((k) => k in entry).map((k) => [k, entry[k]]));
    patchRegistryEntry(key, {}, buildV3(existing, seed, null, key));
    (regLines.join(EOL) === before ? report.unchanged : report.synced).push({ key, kind: 'asset-seed' });
  }
}

// ------------------------------------------------------------------ write + verify
const newReg = regLines.join(EOL);
if (newReg !== REG_RAW) {
  const parsed = JSON.parse(newReg); // must stay valid JSON
  if (parsed.length !== regParsed.length) throw new Error('registry entry count changed');
  const touched = new Set([...report.synced, ...report.unchanged].map((s) => s.key));
  for (let i = 0; i < parsed.length; i++) {
    if (parsed[i].asset_key !== regParsed[i].asset_key) throw new Error('registry order changed');
    if (!touched.has(parsed[i].asset_key) && JSON.stringify(parsed[i]) !== JSON.stringify(regParsed[i])) throw new Error(`untouched entry modified: ${parsed[i].asset_key}`);
  }
}
const regChanged = newReg !== REG_RAW;
const wouldChange = regChanged || fruDirty;
if (!flags.has('dry-run') && !flags.has('check')) {
  if (regChanged) fs.writeFileSync(REG_PATH, newReg);
  if (fruDirty) fs.writeFileSync(FRU_PATH, JSON.stringify(frCat, null, 2) + '\n');
}

if (flags.has('json')) console.log(JSON.stringify({ ...report, would_change: wouldChange }, null, 2));
else {
  for (const s of report.synced) console.log(`SYNC   ${s.kind.padEnd(10)} ${s.key} ${s.asset_version ? 'v=' + s.asset_version : ''} ${s.lod ? s.lod.join('/') : ''}`);
  for (const s of report.unchanged) console.log(`SAME   ${s.kind.padEnd(10)} ${s.key}`);
  for (const k of report.unregistered) console.log(`UNREG  v3.1 GLB has no registry/FRU entry (skipped): ${k}`);
  for (const w of report.warnings) console.log(`WARN   ${w}`);
  for (const e of report.errors) console.log(`ERROR  ${e}`);
  console.log(`summary: synced=${report.synced.length} unchanged=${report.unchanged.length} unregistered=${report.unregistered.length} legacy_skipped=${report.legacy_skipped} warnings=${report.warnings.length} errors=${report.errors.length}${flags.has('dry-run') || flags.has('check') ? ' (no files written)' : ''}`);
}
process.exit(report.errors.length || (flags.has('check') && wouldChange) ? 1 : 0);
